# Contrato del flujo editorial del CMS Core

**PROPUESTA DE CONTRATO — PENDIENTE DE RATIFICACIÓN**  
Fase 1.1 · Revisión 0.1

## 1. Objetivo y alcance

Definir el comportamiento observable de ocho operaciones de `Document` bajo `/api/v1`, desde su creación hasta el retiro editorial. El contrato aplica al blog personal, la landing personal y la landing del CMS. El modelo de identidad de proyectos, el CRUD de plantillas, el protocolo de previsualización, las métricas y el almacenamiento de operaciones quedan para sus fases respectivas.

## 2. Consumidores autorizados

| Consumidor | Alcance |
| --- | --- |
| Autor mediante CMS Admin | Crear, consultar, editar, solicitar revisión, publicar, archivar y eliminar borradores mediante la autenticación administrativa existente. |
| Agente experto | Recibir una versión concreta y entregar su dictamen mediante un callback autenticado. El autor conserva la decisión de publicación. |
| Pipeline estático | Consumir la versión autorizada para publicación. Puede consultar el documento asignado mediante credencial de servicio y dentro del alcance del trabajo. |
| Servicio de previsualización | Consultar el documento autorizado para una sesión. La autorización detallada de la sesión se define con ese vecino. |

La consola y los actores de servicio están previstos en el PDF, pp. 7–11. El ámbito por trabajo o sesión y la separación de credenciales son **interpretaciones propuestas**. En esta fase se conserva la figura administrativa actual para representar al autor.

## 3. Glosario editorial

| Término | Significado |
| --- | --- |
| Versión editorial | Identidad lógica de un contenido efectivo, con su lienzo, metadatos y contexto de plantilla. Cambia ante una modificación efectiva de los campos editoriales. Recibir un dictamen, publicar o archivar puede cambiar `updated_at` sin cambiar por sí solo la versión revisada. |
| Solicitud de revisión | Encargo de auditoría vinculado al documento, su versión y un identificador de solicitud. Un segundo envío posterior tiene identidad propia. |
| Dictamen vigente | Dictamen aceptado para la solicitud que corresponde a la versión actual. `latest_review` lo proyecta en la API; `findings: []` indica que el agente informó sin observaciones. Su ausencia también puede representar una revisión pendiente. |
| Plantilla congelada | Copia inmutable de `layout_structure`, `metadata_contract` y `allow_published_edit` al publicar. |
| Compilación y entrega | Compilar produce un artefacto para una versión. Entregar promueve esa versión o confirma su retiro en el destino público. |

## 4. Modelo de estados

| Estado | Significado |
| --- | --- |
| `BORRADOR` | Documento en preparación. Admite edición, revisión solicitada, eliminación y publicación directa provisional. |
| `EN_REVISION` | El encargo de revisión está aceptado. Puede estar pendiente o tener dictamen vigente. La corrección devuelve el documento a borrador. |
| `PUBLICADO` | El autor autorizó una versión editorial. Su disponibilidad pública se comprueba por separado. |
| `ARCHIVADO` | Estado terminal. Conserva el historial editorial y permite consulta autorizada. El retiro público tiene seguimiento separado. |

El recorrido principal es `BORRADOR → EN_REVISION → PUBLICADO → ARCHIVADO` (PDF, p. 3). La publicación directa desde borrador figura en el endpoint del PDF (p. 9). Se incorpora como alternativa provisional hasta ratificar si el curso exige revisión obligatoria.

## 5. Diagrama de estados

~~~mermaid
stateDiagram-v2
    [*] --> BORRADOR: crear
    BORRADOR --> BORRADOR: editar
    BORRADOR --> EN_REVISION: enviar a revisión
    EN_REVISION --> EN_REVISION: registrar dictamen vigente
    EN_REVISION --> BORRADOR: editar
    EN_REVISION --> PUBLICADO: publicar
    BORRADOR --> PUBLICADO: publicar directamente (provisional)
    PUBLICADO --> PUBLICADO: editar si la plantilla congelada lo permite
    PUBLICADO --> ARCHIVADO: archivar
    BORRADOR --> [*]: eliminar físicamente
~~~

Consultar conserva el estado y los datos. Las transiciones a sí mismo representan operaciones que pueden producir efectos sin cambiar de estado.

## 6. Invariantes y clasificación

| Regla | Clasificación | Fuente y efecto |
| --- | --- | --- |
| Un publicado jamás vuelve a borrador o revisión. Un archivado es terminal e inmutable. Los documentos que llegaron a publicación o archivo se conservan físicamente. | **REQUISITO EXPLÍCITO** | PDF p. 3, invariantes 1–3, y p. 10, §13. |
| Publicar congela las tres propiedades de plantilla. La edición publicada usa la bandera y el contrato congelados. Una edición publicada permitida vuelve a disparar compilación. | **REQUISITO EXPLÍCITO** | PDF p. 3, invariantes 4–5, y p. 8, §7. Una edición de la plantilla activa carece de efecto sobre el snapshot. |
| El autor puede corregir en revisión y volver a borrador o autorizar la publicación con observaciones. Todos los metadatos obligatorios deben estar presentes y ser válidos para publicar. | **REQUISITO EXPLÍCITO** | PDF p. 3, invariante 6, y pp. 8–9, §§7 y 11. Una observación editorial admite confirmación. Un error de datos devuelve `422` aun con override. |
| La versión revisada y la solicitud deben corresponder al dictamen. Al editar en revisión se cierra la solicitud y desaparece su dictamen de `latest_review`. Los dictámenes se conservan como historial. | **INTERPRETACIÓN PROPUESTA** | PDF pp. 3 y 9. La aplicabilidad se determina por versión y solicitud, no por `audited_at` ni por el estado por sí solos. Se conserva un dictamen aplicable al publicar o archivar la misma versión. Una edición publicada efectiva deja de proyectarlo. |
| Publicación directa, confirmación de observaciones, revisión pendiente y DELETE durante revisión. | **REQUIERE RATIFICACIÓN** | PDF pp. 3, 9–10. Se aplican provisionalmente las reglas de §§8–9 y las alternativas de §13. |
| El lienzo y el snapshot ya tienen representación SQL. El flujo HTTP sigue usando Markdown y tres estados operativos. | **DIFERENCIA RESPECTO AL CÓDIGO ACTUAL** | [Schema actual](../app/schemas/document.py#L12) · [Estados](../app/domain/enums.py#L6) · [Modelo ORM](../app/infrastructure/database/models/document.py#L48). |

**Estructuras aprovechables.** `documents` ya dispone de estado, snapshot y timestamps. `canvas_blocks` conserva el orden y `review_reports` tiene ID único y relación con el documento. Estas estructuras sirven para materializar contenido y dictámenes. La correlación verificable con una solicitud y una versión sigue pendiente de diseño de persistencia. El timestamp de un dictamen no acredita su aplicabilidad.

## 7. Tabla de transiciones y rechazos

**A** indica autor mediante CMS Admin. **R** indica agente revisor. **L** indica lectura autorizada conforme a §2. Se aplican los errores comunes de §8.

| Estado inicial | Operación · actor | Precondiciones | Estado resultante | Persistencia, revisión y publicación | HTTP |
| --- | --- | --- | --- | --- | --- |
| Sin documento | Crear · A | Payload válido, plantilla compatible y slug libre | `BORRADOR` | Crea documento y lienzo. Sin encargo ni generación. | `201`. `409` por slug y `422` por entrada. |
| Cualquiera | Consultar · L | Documento existente y acceso al recurso | Igual | Proyecta documento y dictamen vigente si existe. Sin efectos secundarios. | `200` o `404` si no existe. |
| `BORRADOR` | Editar · A | Lienzo válido y plantilla compatible | `BORRADOR` | Actualiza contenido y versión cuando hay cambios. Sin generación. | `200`, `409`, `422`. |
| `EN_REVISION` | Editar · A | PUT válido, incluso si reenvía los mismos campos | `BORRADOR` | Actualiza contenido si cambió y cierra el encargo. El dictamen previo sale de la proyección. Sin generación. | `200`, `409`, `422`. |
| `PUBLICADO` | Editar · A | Snapshot autoriza, payload válido y ruta/plantilla asociada estables | `PUBLICADO` | Persiste versión nueva si cambió. Conserva snapshot y fecha original. Desvincula el dictamen de la versión anterior y acepta recompilación. | `200/202` con cambios. `200` sin cambios. `409` por bloqueo y `422` por entrada. |
| `ARCHIVADO` | Editar · A | Ninguna edición permitida | Igual | Sin cambios ni trabajo exterior. | `409`. |
| `BORRADOR` | Enviar a revisión · A | Contenido textual y posibilidad de aceptar el encargo | `EN_REVISION` | Registra la transición y vincula solicitud y versión. Sin generación. | `200/202`, `422` sin texto, `503` si no puede aceptar el encargo. |
| `EN_REVISION`, `PUBLICADO`, `ARCHIVADO` | Enviar a revisión · A | Estado incompatible para solicitud nueva | Igual | Sin efectos. | `409`. |
| `EN_REVISION` | Recibir dictamen · R | Servicio autorizado, solicitud abierta, versión vigente y payload válido | `EN_REVISION` | Persiste como máximo un dictamen aceptado por solicitud y lo proyecta en `latest_review`. Sin generación. | `200`, `409` por conflicto, `422` por entrada. |
| `BORRADOR`, `PUBLICADO`, `ARCHIVADO`, o revisión diferente en curso | Recibir dictamen nuevo · R | La solicitud llegó tarde o quedó invalidada | Igual | Sin efectos. La repetición exacta de un éxito sigue §8. | `409` para documento existente. |
| `BORRADOR` o `EN_REVISION` | Publicar · A | Metadatos completos y válidos, confirmación si hay observaciones vigentes, trabajo aceptado | `PUBLICADO` | Copia la plantilla, fija `published_at`, cierra el encargo y acepta generación de esta versión. | `200/202`, `409`, `422`, `503` si no puede aceptar el trabajo. |
| `PUBLICADO` o `ARCHIVADO` | Publicar · A | Estado incompatible para publicación inicial | Igual | Sin nueva publicación. | `409`. |
| `PUBLICADO` | Archivar · A | Retiro aceptado de forma durable | `ARCHIVADO` | Conserva documento e historial. Registra retiro público y deja inelegibles para promoción los builds anteriores. | `200` o `503` si no puede aceptar el retiro. |
| `BORRADOR`, `EN_REVISION` o `ARCHIVADO` | Archivar · A | Estado incompatible para un nuevo archivado | Igual | Sin efectos. | `409`. |
| `BORRADOR` | Eliminar · A | Sin publicación previa | Sin documento | Eliminación física, incluidas relaciones dependientes. Sin retiro público. | `204`, sin cuerpo. |
| `EN_REVISION`, `PUBLICADO` o `ARCHIVADO` | Eliminar · A | Revisión activa o historial publicado | Igual | Sin efectos. Editar en revisión devuelve primero a borrador, según la política provisional. | `409`. |

El estado de origen se confirma al aplicar los efectos. Las operaciones competidoras se ordenan respecto del mismo documento. Un callback que pierde la carrera contra una edición o publicación se trata como tardío.

## 8. Contratos HTTP editoriales

**Convenciones.** Todas las filas usan el prefijo `/api/v1`. Aplica `Authorization: Bearer …` con la sesión existente para la consola y autorización de servicio para los vecinos. Los cuerpos se envían como `application/json`. Responden `401` si la credencial falta o es inválida, `403` si carece de privilegio, `404` si el recurso solicitado no existe, `422` si la entrada incumple el contrato, `409` ante conflicto de estado o versión, `503` si la operación es temporalmente incapaz de aceptar el trabajo requerido, y `500` para un fallo interno inesperado. Estos códigos transversales, donde no estén expresamente definidos en el PDF, son propuesta. Los errores no exponen detalles internos. Un fallo antes de la aceptación deja el estado editorial previo.

**Idempotencia.** Se adopta provisionalmente la exigencia de `Idempotency-Key` en las operaciones con TTL explícito. Falta de clave en esas operaciones devuelve `422`. Tras autorizar al actor, una repetición exacta dentro del TTL recupera el mismo código y cuerpo de aceptación original, incluso si más tarde cambió el estado. Se evalúa antes de las precondiciones de una operación nueva. Una clave repetida con payload diferente en el mismo ámbito devuelve `409`. El ámbito propuesto es actor, método, ruta concreta y clave. Una solicitud idéntica aún sin resultado retorna `409` reintentable y no duplica efectos. Un fallo previo a la aceptación permite reintentar con la misma clave y carga. La tabla de relevo de p. 11 pide claves en las mutaciones de estado, pero §§7 y 13 no fijan clave ni TTL para PUT y DELETE. Se especifican sin esa exigencia hasta ratificarla. Repetir un DELETE consumado obtiene `404`.

**Presupuesto.** El PDF fija 10 s para las ocho operaciones. Bajo esta propuesta, `202` indica que el Core aceptó de forma durable una operación y queda procesamiento o entrega al vecino pendiente. La respuesta se emite dentro del presupuesto. Si no puede garantizar la aceptación dentro de los 10 s, devuelve `503` según la regla de no aceptación. No se incorpora `202` a archive en esta propuesta.

| Método y ruta · actor | Objetivo y request conceptual | Response y reglas específicas | Clave y dependencia | Diferencia frente al Core actual |
| --- | --- | --- | --- | --- |
| `POST /documents` · A | Alta. `title`, `slug`, `content_type`, `template_id`, `metadata_values?`, `canvas_blocks[]`. | `201` con `document_id, status, slug, template_id, updated_at`. `409` slug repetido. `422` plantilla inexistente o incompatible. PDF p. 7, §5. | 24 h. Catálogo y persistencia del Core. | El DTO usa `content`, requiere metadatos y devuelve `404` para plantilla ausente. |
| `GET /documents/{document_id}` · L | Consulta por UUIDv7 en ruta. | `200` con `document_id, title, slug, content_type, status, template_id, frozen_template?, metadata_values?, canvas_blocks, latest_review?, updated_at, published_at?`. `404` si falta. PDF pp. 7–8, §6. | Sin clave. Lectura del Core. | Proyección simplificada y acceso administrativo. |
| `PUT /documents/{document_id}` · A | Reemplazar contenido. `title`, `slug`, `template_id?`, `metadata_values?`, `canvas_blocks[]`. Provisionalmente, omitir `template_id` conserva la referencia y omitir `metadata_values` equivale a `{}`. | `200/202` con `document_id, status, updated_at, recompilation_triggered`. La bandera es verdadera si se aceptó recompilar una versión nueva. En `PUBLICADO` valida con snapshot y rechaza cambios de slug o plantilla con `409` mientras se ratifica esa política. En revisión, un PUT válido cierra el encargo. PDF p. 8, §7. | Sin TTL explícito. Generador solo en edición publicada efectiva. | Exige plantilla en la entrada, usa Markdown y política activa y siempre responde síncronamente. |
| `POST /documents/{document_id}/submit-review` · A | Solicitar revisión de borrador existente. Sin cuerpo. Exige al menos un fragmento textual significativo para el agente, excluyendo espacios, bloques solo visuales e indicadores estructurales. | `200` con `document_id, status=EN_REVISION, latest_review` si el dictamen pudo registrarse dentro del plazo, o `202` con el mismo estado y dictamen ausente si queda pendiente. `409` si el estado no admite envío y `422` si carece de texto. PDF pp. 8–9, §9. | 1 h. Agente. | Ruta pendiente. |
| `POST /documents/{document_id}/review-report` · R | Callback. `report_id` UUIDv7, `findings[]` y `audited_at` con zona horaria. Encabezado propuesto `Review-Request-Id` con identidad de la solicitud y correlación del lado Core. | `200` con `document_id, status=EN_REVISION, report_id, updated_at`. `409` para solicitud tardía, dictamen contradictorio o versión incompatible. `422` si falta la referencia propuesta o el contenido es inválido. PDF p. 9, §10. | 24 h. Credencial del agente con alcance de callback. | Tabla y relación existentes, ruta pendiente. |
| `POST /documents/{document_id}/publish` · A | Autorizar una publicación inicial. Body propuesto con `override_review_warnings` booleano, por defecto `false`, y `review_report_id?` para vincular una confirmación a las observaciones mostradas. Un cliente antiguo sin cuerpo equivale a `false`. | `200/202` con `document_id, status=PUBLICADO, frozen_template, published_at`. `409` para estado prohibido o confirmación ausente, obsoleta o contradictoria. `422` para datos inválidos. PDF p. 9, §11. | 24 h. Generador estático. | Hoy publica desde borrador sin body, snapshot ni `202`. POST renderiza localmente. |
| `POST /documents/{document_id}/archive` · A | Archivar un publicado. Sin cuerpo. | `200` con `document_id, status=ARCHIVADO, updated_at`. `409` para otro estado. Provisionalmente, `200` confirma el archivado y la aceptación durable del retiro, cuyo resultado público se sigue por separado. PDF p. 9, §12. | 24 h. Generador o mecanismo de retiro. | POST regenera Quarto localmente. LANDING cambia de estado en BD. |
| `DELETE /documents/{document_id}` · A | Eliminar físicamente un borrador. Sin cuerpo. | `204` sin cuerpo. `409` para publicados, archivados y, provisionalmente, en revisión. PDF p. 10, §13. | Sin TTL explícito. Persistencia del Core. | Coincide para los tres estados operativos actuales. |

El contrato objetivo usa `canvas_blocks` ordenados y no vacíos (PDF p. 3). Se pueden guardar borradores con faltantes en metadatos requeridos. Los valores proporcionados se validan contra su contrato. Para publicar y editar un publicado se exigen todos los requeridos. La compatibilidad temporal con `content` queda pendiente según §13.

En una operación nueva, se verifica el estado, luego la validez de los datos y por último la confirmación de observaciones. La aceptación editorial y el compromiso de tramitar el trabajo externo forman una sola decisión. Los vecinos reciben la versión autorizada después de esa aceptación.

## 9. Interacción con el agente revisor

1. El autor solicita revisión en CMS Admin. El Core valida estado y texto, acepta la solicitud vinculada a la versión y facilita al agente el contenido mínimo para su análisis. Si el agente está temporalmente indisponible pero se puede garantizar entrega diferida, el documento queda `EN_REVISION` con `202`. Si la solicitud no puede aceptarse, responde `503` y permanece `BORRADOR`.
2. El agente envía observaciones o una lista vacía. El Core comprueba identidad, solicitud y versión. Un callback idéntico con el mismo `report_id`, la misma solicitud y la misma carga devuelve el recibo original sin efectos adicionales, incluso si cambia la clave. Esta deduplicación de dominio se propone mientras exista el dictamen. Reusar el ID con datos diferentes o enviar un segundo dictamen distinto para la misma solicitud devuelve `409`.
3. Editar una revisión cierra su solicitud. Un dictamen de esa solicitud se rechaza aunque el documento haya vuelto a `EN_REVISION` bajo una nueva solicitud. Si el documento ya fue eliminado, el callback nuevo recibe `404`. Un fallo definitivo del agente deja el documento en revisión con diagnóstico visible por un mecanismo futuro. El autor puede editar para volver a borrador o publicar según la política siguiente.

| Dictamen al autorizar | Política provisional de publicación |
| --- | --- |
| Vigente y sin observaciones | Procede con override omitido o `false`. `true` sin un dictamen con observaciones se rechaza con `409`. |
| Vigente y con observaciones | Procede únicamente con `override_review_warnings=true` y `review_report_id` igual al dictamen vigente. Si falta la confirmación o el dictamen cambió, devuelve `409`. |
| Sin dictamen ni trabajo activo | Procede con override omitido o `false` en estado elegible. La consola muestra que no hay dictamen vigente. |
| Revisión pendiente | Provisionalmente procede con override omitido o `false`. La consola informa que el dictamen aún no está disponible antes de que el autor confirme. Publicar cierra la solicitud y el callback posterior recibe `409`. |

Un ID de confirmación enviado con override falso se considera contradictorio y devuelve `409`. El Core evalúa el dictamen vigente al aplicar la operación. Si llegó un dictamen con observaciones entre la confirmación visual y el envío, exige confirmar esas observaciones. Ningún resultado del agente avanza el estado editorial automáticamente.

La revisión cubre el contenido y el contexto efectivamente enviados al agente. Si cambia ese contexto antes de publicar, el Core considera obsoleto el dictamen para esa versión efectiva y aplica la política de ausencia de dictamen. Al publicar valida siempre con la plantilla efectiva y congela la misma copia que validó.

## 10. Interacción con el generador estático

La siguiente política de entrega es **provisional**. El estado editorial pertenece al Core. El resultado de compilación y el resultado de entrega pertenecen a la operación externa y pueden variar por versión.

| Situación | Comportamiento observable |
| --- | --- |
| Publicación o edición publicada con entrega de trabajo confirmada dentro de 10 s | `200` con la transición o edición confirmada. El generador recibe la versión y su snapshot. La respuesta puede coexistir con una compilación o una promoción pendiente. |
| Entrega del trabajo supera 10 s o debe diferirse y existe aceptación durable | `202`. La versión queda `PUBLICADO` editorialmente. La consola comunica que todavía falta comprobar la entrega pública. |
| Indisponibilidad antes de aceptar el trabajo | `503`. La solicitud carece de efectos editoriales y puede reintentarse. |
| Compilación falla después de la aceptación | El estado editorial se conserva y se informa el fallo de la operación externa. Mantener la última versión pública válida, si existe. El reintento usa la versión ya autorizada y evita duplicar efectos. |
| Edición de una publicación permitida | Persiste una versión nueva con el mismo snapshot. Una salida más antigua queda inelegible para sustituir una versión más reciente. |
| Archivado aceptado | `200` y `ARCHIVADO`. Se acepta el retiro de forma durable y se impide promover builds del documento archivado. La entrega se confirma cuando desaparecen la URL publicada y sus referencias públicas controladas, incluido el catálogo cuando aplique. |
| Retiro público falla después de la aceptación | El documento permanece `ARCHIVADO`. La consola informa que la versión aún podría estar accesible y el retiro queda disponible para reconciliación o reintento. |

La fase de generación debe acordar correlación de trabajo con versión, idempotencia hacia el vecino, evidencia de retirada, orden de promoción, política de reintentos y consulta del resultado. La autorización de compilación cubre versiones publicadas, con exclusión de borradores y revisiones.

## 11. Casos de aceptación

**E** indica requisito explícito. **P** indica propuesta pendiente. Cuando aparecen ambos, el resultado combina una regla del PDF y una condición operativa propuesta.

| Caso | Precondición | Acción | Resultado esperado | Estado final | HTTP | Clase |
| --- | --- | --- | --- | --- | --- | --- |
| 01 | Plantilla compatible y slug libre | Crear con lienzo válido y clave | Persiste documento y bloques | `BORRADOR` | 201 | E |
| 02 | Borrador existente | Editar contenido válido | Guarda cambios sin compilar | `BORRADOR` | 200 | E |
| 03 | Borrador con texto | Solicitar revisión, dictamen pendiente | Registra solicitud y versión | `EN_REVISION` | 202 | E/P |
| 04 | Documento publicado | Solicitar revisión nueva | Rechaza por estado | `PUBLICADO` | 409 | E |
| 05 | Solicitud abierta y agente autorizado | Enviar dictamen válido | Persiste y proyecta el dictamen | `EN_REVISION` | 200 | E/P |
| 06 | Nueva revisión activa tras corregir y reenviar | Entregar por primera vez el dictamen de la solicitud anterior | Rechaza el callback obsoleto | `EN_REVISION` | 409 | P |
| 07 | Dictamen ya aceptado | Repetir callback idéntico incluso con clave diferente | Devuelve el recibo original. Un solo dictamen | Igual | 200 | E/P |
| 08 | Revisión con dictamen | Editar lienzo | Cierra solicitud y retira dictamen de la proyección. Conserva el historial | `BORRADOR` | 200 | E/P |
| 09 | Revisión sin observaciones, datos válidos, vecino confirma recepción | Publicar | Confirma versión, snapshot y encargo de compilación | `PUBLICADO` | 200 | E/P |
| 10 | Borrador, datos válidos, vecino confirma recepción | Publicar directamente | Autoriza publicación bajo la alternativa provisional | `PUBLICADO` | 200 | E/P |
| 11 | Dictamen vigente con observaciones, vecino confirma recepción | Publicar con override y referencia al dictamen | Autoriza la publicación y cierra la revisión | `PUBLICADO` | 200 | E/P |
| 12 | Metadato requerido ausente o inválido | Publicar, incluso con override | Rechaza antes de congelar o compilar | Igual | 422 | E |
| 13 | Plantilla identificable y datos completos | Publicar, con trabajo diferido | Snapshot exacto de las tres propiedades | `PUBLICADO` | 202 | E/P |
| 14 | Publicación con snapshot | Cambiar la plantilla activa y consultar el documento | Proyección conserva el snapshot original | `PUBLICADO` | 200 en GET | E |
| 15 | Snapshot con edición deshabilitada | Editar contenido | Rechaza sin efectos | `PUBLICADO` | 409 | E |
| 16 | Snapshot habilitado y metadatos válidos | Editar contenido y diferir compilación | Mantiene snapshot y fecha inicial, acepta recompilación | `PUBLICADO` | 202 | E/P |
| 17 | Documento publicado y retiro aceptado | Archivar | Historial intacto y retiro pendiente de confirmación pública | `ARCHIVADO` | 200 | E/P |
| 18 | Archivado existente | Editar | Rechaza sin efectos | `ARCHIVADO` | 409 | E |
| 19 | Borrador existente | Eliminar | Elimina documento y relaciones dependientes | Sin documento | 204 | E |
| 20 | Publicado o archivado | Eliminar | Preserva documento e historial | Igual | 409 | E |
| 21 | En revisión | Eliminar | Rechaza hasta volver a borrador | `EN_REVISION` | 409 | P |
| 22 | Agente indisponible | Solicitar revisión | Con entrega diferida durable acepta el encargo. Sin esa garantía, rechaza | `EN_REVISION` o `BORRADOR` | 202 o 503 | P |
| 23 | Generador indisponible al publicar | Publicar | Con aceptación durable difiere. Sin aceptación no congela ni cambia estado | `PUBLICADO` u origen | 202 o 503 | P |
| 24 | Mutación aceptada con clave dentro del TTL | Repetir con misma carga o reutilizar clave con carga distinta | Recupera recibo original o rechaza conflicto. No repite efectos | Igual | Código original o 409 | E/P |
| 25 | Revisión pendiente y datos válidos, trabajo aceptado dentro del plazo | Publicar con override falso. Entregar después el dictamen | Publica y rechaza el callback nuevo por tardío | `PUBLICADO` | 200 y 409 | P |
| 26 | Dictamen vigente con observaciones | Publicar sin override o con referencia obsoleta | Solicita confirmación del dictamen vigente | `EN_REVISION` | 409 | P |
| 27 | Borrador con bloques sin texto | Solicitar revisión | Rechaza antes de aceptar encargo | `BORRADOR` | 422 | E/P |
| 28 | Archivado aceptado y aún visible | Falla el retiro público | Expone fallo de entrega, preserva estado y permite reintento del retiro | `ARCHIVADO` | Sin respuesta editorial nueva | P |
| 29 | Publicación histórica sin snapshot confiable | Editar | Bloquea edición hasta definir tratamiento histórico | `PUBLICADO` | 409 | P |
| 30 | Publicación aceptada y última salida válida existente | Falla compilación posterior | Registra fallo, conserva la salida pública válida y permite reintentar la versión autorizada | `PUBLICADO` | Sin respuesta editorial nueva | P |
| 31 | Dictamen idéntico ya aceptado. El documento fue archivado después | Repetir callback autorizado | Recupera el recibo original, sin mutar el archivado | `ARCHIVADO` | 200 | P |

## 12. Diferencias respecto a la implementación actual

- El enum de aplicación conserva tres estados, aunque el ORM y el `CHECK` original contemplan `EN_REVISION`. `workflow.py` reserva rutas de revisión sin implementarlas. [Enum](../app/domain/enums.py#L6) · [ORM](../app/infrastructure/database/models/document.py#L48) · [Workflow](../app/api/v1/endpoints/workflow.py#L1)
- El DTO actual usa `content` Markdown. La revisión `0003_simplify_documents` añadió texto y fecha de creación conservando las estructuras previas. [Schemas](../app/schemas/document.py#L12) · [0001](../alembic/versions/0001_initial_cms_schema.py#L36) · [0003](../alembic/versions/0003_simplify_documents.py#L17)
- POST publicado es inmutable por tipo. LANDING publicada depende de plantillas activas. Los endpoints actuales publican desde borrador, generan Quarto local para POST y no exponen el snapshot ni las condiciones asíncronas e idempotentes especificadas aquí. [Servicio de documentos](../app/services/document_service.py#L112) · [Rutas actuales](../app/api/v1/endpoints/documents.py#L72) · [Plan actual](implementation-plan.md#L29)
- Las pruebas actuales cubren el comportamiento simplificado, publicación con rollback y archivado local. Los casos de §11 describen el objetivo de implementación. [Documentos](../tests/test_documents.py#L125) · [Publicación](../tests/test_quarto_publish.py#L18) · [Archivado](../tests/test_quarto_archive.py#L88)

## 13. Decisiones pendientes de ratificación

| Decisión | Alternativa de trabajo |
| --- | --- |
| Revisión obligatoria frente a publicación directa | Mostrar el recorrido de cuatro estados como principal. Conservar publicación directa por §11 del PDF hasta recibir una regla docente más estricta. |
| Semántica exacta de `override_review_warnings` | Valor por defecto falso. Exigir verdadero y referencia al dictamen vigente únicamente para confirmar observaciones. |
| Eliminar `EN_REVISION` | Exigir retorno a borrador. El título de DELETE habla de borradores y la regla de rechazo solo enumera publicados y archivados. |
| Revisión pendiente o agente indisponible | Permitir la decisión informada del autor con revisión pendiente. Aceptar `202` solo con continuidad garantizada. |
| Correlación entre solicitudes, versiones y dictámenes | Usar identidad de solicitud vinculada a versión y documento. Definir persistencia y credencial en la fase de integración. |
| Publicación editorial y entrega efectiva | Conservar cuatro estados y llevar resultados de compilación y de entrega por versión. Ratificar qué evidencia debe presentar la consola. |
| Éxito del archivado | Confirmar `200` al archivar y registrar el retiro de forma durable. Si la entrega es requisito para el `200`, ratificar el plazo y el tratamiento del fallo. |
| Compatibilidad con `content` Markdown | Adoptar bloques como contrato objetivo. Conservar el original e introducir, si hace falta, una entrada de compatibilidad explícita y reversible con una sola representación canónica. |
| Snapshots históricos | Usar evidencia de la publicación original. Si falta, conservar la publicación y bloquear edición con `409` hasta resolver su procedencia. |
| Campos editables en publicaciones | Permitir título, bloques y metadatos si el snapshot lo autoriza. Mantener ruta y referencia de plantilla hasta definir compatibilidad, redirecciones y trazabilidad. |
| Idempotencia de PUT y DELETE | Aplicar los TTL explícitos del PDF. Ratificar si la exigencia general de p. 11 se extiende a PUT y DELETE, y con qué vigencia. |

## 14. Dependencias vecinas

| Vecino | Contrato pendiente para su fase |
| --- | --- |
| Agente experto | Recepción de versión, payload textual, identidad de solicitud, autenticación y manejo de reintentos. |
| Generador estático y hosting | Entrada de snapshot, operación por versión, retiro, promoción y comprobación pública. Quarto es el motor previsto. |
| CMS Admin | Confirmaciones del autor, manejo de `409` y `422`, claves idempotentes y presentación diferenciada de revisión y entrega pendientes. |
| Previsualización | Lectura autorizada por documento y sesión, y render aislado. |
| Identidad de proyectos y analítica | Asignación estable de documento a proyecto, destino y ruta. La analítica conserva su frontera externa. |

## 15. Referencias

- [Especificación académica CMS Core](<../../referencias-material/Especificacion_API_CMS_Core_v1 (2).pdf>), p. 3 para invariantes, pp. 7–10 para §§5–13 de operaciones y pp. 10–11 para el relevo entre consumidores. No se extrapolan reglas de celdas truncadas.
- [Manual académico API-First](<../../referencias-material/api-first material (2).pdf>), pp. 1–5 para consumidores, invariantes, condiciones operativas, ejemplos y contratos vecinos.
- [Modelos de dominio](../app/domain/models.py), [modelo de bloques](../app/infrastructure/database/models/canvas_block.py) y [modelo de dictámenes](../app/infrastructure/database/models/review_report.py).
