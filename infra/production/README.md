# Puesta en producción del CMS

## Volumen multimedia

La API escribe los WebP inmutables en `CMS_MEDIA_DIR`. El worker de Quarto monta el mismo volumen en solo lectura. Compose usa `media-data` en `/data/media`, con propietario UID/GID 10001. El volumen requiere soporte de enlaces duros. No lo sitúes bajo las fuentes Quarto, la salida pública ni un directorio efímero. El proxy admite hasta 10 MiB exclusivamente para la ruta de carga.

Para el respaldo coordinado, detén las cargas, cambios editoriales y consumidores de compilación. Toma un `pg_dump -Fc` y archiva el volumen `media-data` desde un proceso operador con el volumen en solo lectura. Registra el SHA-256 de ambos respaldos y protégelos de acceso público. En una restauración aislada, restaura primero la base y extrae el volumen en un destino vacío. Antes de iniciar los servicios, verifica permisos y compara los tamaños y SHA-256 del directorio con `media_assets`. Conserva archivos retirados, enlaces editoriales, artefactos y respaldos anteriores mientras puedan ser necesarios para recuperar una versión. [Contrato multimedia](../../cms-api/api-docs/media-library.md)

Esta guía prepara el ensayo y el cambio de destino. La contratación, la copia de datos reales, la promoción y el cambio de DNS requieren aprobación por separado.

## 1. Elegir cuentas y región con $0 MXN

Usa dos proyectos estáticos de Vercel. El proyecto público recibe un único artefacto Quarto con /, /posts/ y /cms/. El proyecto Admin recibe el build Vite. Un servidor Linux persistente aloja Caddy, Core, agente, generador, preview, métricas y workers. PostgreSQL administrado conserva datos editoriales, recibos y outbox. Asigna dominios explícitos a público, Admin, API, preview y analítica, y ubica PostgreSQL cerca del servidor.

El catálogo `/proyectos/` se empaqueta en el mismo artefacto público. La salida Vercel declara revalidación para HTML y los índices `listings.json` y `search.json`, caché inmutable para los WebP identificados por UUID y `no-store` para el marcador de activación. Al validar un entorno de Vercel, comprueba por separado las cabeceras que llegan al navegador y a la CDN. [Cache-Control en Vercel](https://vercel.com/docs/caching/cache-control-headers)

Usa el plan Hobby de la cuenta Vercel existente si el espacio institucional resulta elegible para este proyecto académico no comercial. Evalúa Oracle Always Free para la VM, PostgreSQL privado en esa VM o Neon Free, y un túnel temporal como contingencia. La [preparación gratuita](PREPARACION-GRATUITA.md) fija cuotas, orden, requisitos de cuentas y pasos para el ensayo antes de ejecutar esta guía.

Mantén una sola compilación concurrente. Mide RAM, disco, tiempo de render, latencia y reinicios. El sitio estático se mantiene en Vercel durante una caída de la VM. El plano editorial, WebSocket y SQLite dependen de esa máquina. Una réplica de preview conserva el control de ticket de un solo uso en memoria. El modelo carece de redundancia y de una garantía comprobada de disponibilidad.

## 2. Preparar servidor, secretos e imágenes

Configura firewall del proveedor con 80/TCP y 443/TCP públicos y SSH restringido al operador. La VM necesita salidas hacia PostgreSQL, ACME y el dominio Vercel. Caddy usa CORS de orígenes exactos, limita cuerpos y plazos y solo expone los endpoints de navegador. Los callbacks del agente, el generador y las consultas privadas de métricas se mantienen en loopback o fuera de las rutas públicas. Configura un límite de peticiones por cliente para login e ingesta en el perímetro. Los healthchecks prueban los procesos HTTP; complementa con alertas de disco, latencia y antigüedad del outbox. Los logs de contenedor rotan y las API evitan logs de acceso con entradas de usuario. Revisa el tratamiento de IP y datos en el perímetro.

Crea /etc/cms/production.env desde production.env.example con permisos 0600 y fuera del checkout. Genera cada secreto de forma independiente. Apunta PUBLIC_SOURCES_DIR al checkout frontend fijado por commit y verificado con public-sources.lock.json. La allowlist del registrador decide qué se incorpora. Prepara RELEASE_EXPORT_DIR con permiso de escritura para el UID 10001 y lectura para el publicador. Limita el acceso a Docker a operadores de confianza. En el build React configura VITE_API_BASE_URL y VITE_PUBLIC_SITE_BASE_URL. Mantén credenciales de Vercel en el entorno del publicador, fuera de los contenedores de aplicación.

Desde la raíz del checkout de infraestructura en Linux:

```bash
d() { docker compose --env-file /etc/cms/production.env -f infra/production/compose.yaml "$@"; }
d config --quiet
d build core generator-api review-agent preview metrics
d run --rm --no-deps source-register
```

Copia la revisión SHA-256 que imprime el registro a DELIVERY_SOURCE_REVISION. Si se aprueba adoptar históricos, repite el comando con --exclude-managed-slug SLUG por cada adopción verificada y configura DELIVERY_ADOPTED_SLUGS con la misma lista. Registra los digests de imágenes resultantes para poder reproducir o restaurar el ensayo. Quarto 1.10.18 se fija por versión y checksum para AMD64 y ARM64. El generador ejecuta Quarto en un worker separado sin red. Los procesos ASGI ejecutan Uvicorn sin recarga automática. [Distribución oficial de Quarto](https://github.com/quarto-dev/quarto-cli/releases/expanded_assets/v1.10.18)

## 3. Preparar PostgreSQL y conciliar el historial

Primero haz un ensayo en un destino aislado. Usa endpoints directos, un rol dueño para migraciones y un rol de aplicación con acceso al esquema y DML. Mantén las conexiones con TLS y validación de CA, por ejemplo sslmode=verify-full y sslrootcert=system si el cliente instalado lo admite. Guarda host, nombre de base, usuario, versión y extensiones en el acta. Mantén credenciales en archivos privados de libpq o en un gestor de secretos. Usa el cliente pg_dump de la misma versión mayor de la fuente o posterior. Prefiere un destino de la misma versión mayor o superior al origen. Una copia de PostgreSQL 18 hacia 16 requiere un ensayo específico de compatibilidad y no se presume soportada. [Migración en Neon](https://neon.com/migration) · [pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html)

Para ensayar PostgreSQL 16 en un host con Docker, usa `docker compose -p cms-pg16-rehearsal --env-file /ruta/privada/pg16-fixture.env -f cms-api/compose.yaml up -d postgres` con valores sintéticos, `POSTGRES_DB=cms_core` y un puerto loopback libre. Comprueba versión, PID, directorio y sistema del clúster antes de apuntar `DATABASE_URL` y `TEST_DATABASE_URL`. Prueba instalación limpia, upgrade con históricos, restore y suite pertinente. Detén solo el proyecto Docker identificado al finalizar.

En una ventana autorizada pon el origen en solo lectura operativo. Detén escritor editorial y workers y espera la salida de procesos propios. Reserva una base destino nueva. Configura previamente las entradas cms_source y cms_rehearsal en el archivo privado de servicios libpq. Ejecuta:

```bash
umask 077
psql -X 'service=cms_source' -v ON_ERROR_STOP=1 -c 'SELECT current_database(), current_user, version()'
pg_dump -Fc --no-owner --no-privileges -d 'service=cms_source' -f "$BACKUP/cms.dump"
sha256sum "$BACKUP/cms.dump" > "$BACKUP/cms.dump.sha256"
pg_restore --list "$BACKUP/cms.dump" > "$BACKUP/cms.toc"
sha256sum -c "$BACKUP/cms.dump.sha256"
pg_restore --exit-on-error --single-transaction --no-owner --no-privileges \
  -d 'service=cms_rehearsal' "$BACKUP/cms.dump"
```

Antes de permitir escrituras, aplica alembic heads, upgrade head y current una sola vez con DATABASE_URL del rol migrador y sobre el destino verificado. En Compose usa una única ejecución d run --rm --no-deps -e DATABASE_URL core python -m alembic upgrade head. Exporta DATABASE_URL desde el entorno privado del operador. Vuelve al rol de aplicación para el servicio y limita CREATE/ALTER a mantenimiento. Si la copia ya está en 0009, comprueba la versión y las invariantes directamente. Ejecuta psql -X 'service=cms_rehearsal' -f infra/production/audit.sql y compara los conteos y el historial con el origen. Para una revisión anterior, haz inventario con las columnas de ese punto antes de migrar y usa audit.sql al llegar a 0009.

- **0004.** Clasifica POST existentes como personal-blog. Mantén las LANDING históricas con clasificación pendiente hasta una revisión editorial. Comprueba estados, slug, referencias y frozen_template.
- **0007.** Si el catálogo contiene filas, elige una predeterminada activa. Prefiere una predeterminada previa y desempata por creación más reciente y UUID. Revisa la selección antes de activar editores.
- **Adopción de POST históricos.** Prepara una tabla slug/ruta/UUID, compara contenido, estado, metadatos, bloques y snapshot con el artículo público. Retira de la fuente reservada solo las rutas con sustituto CMS verificado en el manifiesto de ensayo. Conserva el original y su hash como evidencia. Los históricos restantes siguen saliendo de la fuente estática.
- **Commit incierto antiguo.** Compara recibo y estado SQL, log de la operación, revisión del destino, puntero local, checksum del artefacto y URL pública. Deja por escrito si la operación está aplicada, ausente o incierta. Ante incertidumbre bloquea ese destino y conserva artefactos y recibos. Evita reejecutar o editar snapshots hasta decidir con evidencia.
- **Seed.** Arranca el Core, verifica login y llama al seed dos veces desde su loopback. Usa un Bearer de duración limitada obtenido por login y mantenido en memoria o en el entorno de la consola de operador. Ejecuta d exec -e CMS_SEED_TOKEN core python -m app.cli.seed_landings http://127.0.0.1:8000. Comprueba que devuelve los mismos UUID y conserva cualquier edición previa. La publicación de las landings es una acción editorial separada.

Si la copia contiene un destino local anterior, conserva su puntero y artefactos en el respaldo, inventaría los recibos y resuelve todos los PENDING antes de continuar. Con la API pública y el worker de entrega detenidos, el Core interno y el generador API disponibles, y un volumen productivo delivery-data vacío, usa el comando siguiente con los números comprobados en audit.sql. Conserva las operaciones históricas y la revisión deseada. El cursor público del nuevo destino empieza en cero.

```bash
d run --rm --no-deps delivery-worker python -m app.cli.vercel_release rebind-import \
  --expected-desired "$OLD_DESIRED" --expected-public "$OLD_PUBLIC"
```

Genera la primera revisión de producción mediante un cambio editorial aprobado y efectivo. Si hay que retroceder antes de aceptar escrituras nuevas, conserva el destino y vuelve al origen y a su entorno anterior. Si ya hubo escrituras en destino, congela ambos, respalda el destino y concilia el delta antes de reabrir. Una restauración se hace en otro volumen o una base nueva. Conserva el respaldo anterior para análisis.

## 4. Arrancar servicios internos

```bash
d up -d core review-agent generator-api generator-worker preview metrics
# Si importaste un destino histórico, ejecuta aquí rebind-import según el apartado anterior.
d run --rm --no-deps delivery-worker python -m app.cli.delivery_worker --verify-only
d exec core python -m app.cli.create_admin
d up -d review-worker delivery-worker
```

Al importar usuarios, omite el bootstrap de primer administrador. Antes de iniciar el proxy valida configuraciones con d run --rm --no-deps --entrypoint caddy proxy validate --config /etc/caddy/Caddyfile --adapter caddyfile. Luego autoriza d up -d proxy, resuelve DNS y comprueba TLS, CORS, login, callback interno y WSS. Al recrear Core, recrea también los servicios que comparten su namespace. Programa una ventana durante actualizaciones de la VM. Mantén GENERATOR_METRICS_ORIGIN vacío hasta aprobar consentimiento y retención. Sin impresiones publicitarias ni taxonomía de ciclo de vida, el endpoint académico conserva METRICS_INCOMPLETE. Preview aproxima el artefacto y trata Markdown como texto. La comprobación final es sobre Quarto.

## 5. Entrega a Vercel

El publicador supervisado y su ensayo local se documentan en [Ensayo Linux y publicación automática](rehearsal/README.md). Los pasos manuales siguientes sirven para operación controlada y recuperación.

Vincula los dos proyectos al repositorio `253418-m/frontend-aplicacionesweb`. Usa el build React de `cms-admin/` para Admin. Configura el proyecto público para omitir los builds de Git mediante Ignored Build Step. El publicador sube exclusivamente el artefacto Quarto precompilado. [Configuración Git de Vercel](https://vercel.com/docs/project-configuration/git-configuration) Configura los dominios y desactiva la asignación automática de dominios durante staging, incluida la primera entrega. Verifica los IDs y nombres antes de ejecutar los comandos. Usa la CLI en una versión aprobada y fijada del entorno de operador. El proyecto público recibe solo Build Output API v3. Las credenciales de runtime, el checkout, backups, design-spec y fuentes quedan fuera del paquete. Comprueba límites de tamaño y retención de despliegues de tu plan. [Build Output API](https://vercel.com/docs/build-output-api/v3/configuration) · [Límites](https://vercel.com/docs/limits)

### Proyecto Admin

Compila con npm ci y VITE_API_BASE_URL="https://$API_HOST" npm run build desde "$FRONTEND_ROOT/cms-admin" del checkout de frontend fijado. El directorio de trabajo de la CLI será un staging independiente.

```bash
mkdir -p "$ADMIN_STAGE/.vercel/output/static"
cp -a "$FRONTEND_ROOT/cms-admin/dist/." "$ADMIN_STAGE/.vercel/output/static/"
cp "$FRONTEND_ROOT/infra/vercel/admin.output.json" "$ADMIN_STAGE/.vercel/output/config.json"
(cd "$ADMIN_STAGE" && vercel link --project "$ADMIN_PROJECT")
(cd "$ADMIN_STAGE" && vercel deploy --prebuilt --prod --skip-domain)
```

Revisa rutas directas de la SPA y prueba CORS y login en el dominio autorizado para ese entorno. Después de una aprobación, asigna su dominio mediante vercel promote "$ADMIN_CANDIDATE". Mantén un deployment previo identificado para rollback de esta SPA. [Deploy y skip-domain](https://vercel.com/docs/cli/deploy) · [Promote](https://vercel.com/docs/cli/promote)

### Proyecto público

Un único operador con privilegios de promoción mantiene flock exclusivo en el host de publicación. Evita cambios de alias por automatizaciones o desde consola durante esa ventana. En un volumen persistente y privado, registra antes de cada acción la revisión, UUID, SHA-256, destino observado, URL candidata y alias. El empaquetador selecciona la revisión deseada, verifica el inventario completo y copia únicamente sus archivos. El marcador público /__cms-release.json contiene solo revisión, UUID de operación y checksum del ZIP verificado.

```bash
exec 9>/srv/cms/publication.lock
flock -n 9
d exec -T delivery-worker python -m app.cli.vercel_release stage --output "/exports/$RELEASE_DIR"
(cd "$RELEASE_EXPORT_DIR/$RELEASE_DIR" && vercel link --project "$PUBLIC_PROJECT")
(cd "$RELEASE_EXPORT_DIR/$RELEASE_DIR" && vercel deploy --prebuilt --prod --skip-domain --meta "cmsRevision=$REVISION")
```

Usa el número de revisión del recibo de stage para REVISION y registra la URL inmutable devuelta. Verifica que Vercel terminó el deploy con vercel inspect. Si el candidato requiere autenticación, verifica las rutas y checksums mediante el acceso protegido del operador, conservando tokens fuera del paquete. Para un candidato accesible, usa:

```bash
d exec -T delivery-worker python -m app.cli.vercel_release verify --revision "$REVISION" --origin "$CANDIDATE_URL"
```

Antes de cambiar el alias, verifica el marcador del dominio actual. El comando hold fija la revisión bajo el mismo bloqueo de PostgreSQL que usa el outbox. Desde ese momento las nuevas operaciones de publicación que requieran entrega reciben 503 y revierten su transición. El bloqueo persiste después de reinicios. El worker verifica la entrega sin mantener una transacción SQL abierta durante las consultas HTTP. Ejecuta bajo el mismo lock y aprobación:

```bash
d exec -T delivery-worker python -m app.cli.vercel_release hold --revision "$REVISION"
(cd "$RELEASE_EXPORT_DIR/$RELEASE_DIR" && vercel promote "$CANDIDATE_URL")
d exec -T delivery-worker python -m app.cli.vercel_release verify --revision "$REVISION"
```

Si check falla por revisión superada, conserva el dominio y prepara la nueva. Ante una respuesta incierta no repitas a ciegas. Comprueba el dominio estable y el candidato mediante vercel inspect, el marcador y verify. Si el dominio ya sirve la revisión esperada, espera al worker. Si sigue en la anterior y el candidato continúa siendo la revisión deseada, la misma promoción puede reintentarse bajo el lock. Si muestra una revisión posterior o un marcador incompatible, conserva el estado observable y concilia antes de continuar.

El worker consulta el dominio estable antes de avanzar el cursor. Compara el marcador, los bytes de las rutas principales y del documento, y el 404 de una retirada cuando corresponde. Si la prueba falla, la operación sigue PENDING y la consulta se reintenta. Confirma el alias y la operación como LIVE o WITHDRAWN. Ejecuta d exec -T delivery-worker python -m app.cli.vercel_release resume --revision "$REVISION" y registra el resultado. Resume exige que el puntero local y el cursor SQL confirmen la misma versión. Una promoción abandonada requiere conciliación explícita antes de liberar el bloqueo. El rollback editorial normal genera una revisión superior con el contenido recuperado. En una emergencia con cambio de alias hacia atrás, congela escritores y worker hasta conciliar el puntero, el dominio y los recibos. Conserva GitHub Pages activo hasta una aprobación independiente.

## 6. Respaldos periódicos y restauración

Respaldos diarios cifrados fuera de la VM. Conserva 7 diarios y 4 semanales como punto inicial. Prueba la restauración periódicamente en volúmenes nuevos. Separa acceso a DB, archivos de métricas y artefactos. Conserva el artefacto activo, dos anteriores verificados, los pendientes y los candidatos en conciliación. Evalúa compilaciones terminales de más de 30 días solo después de revisar dependencias y espacio. El generador puede compartir archivos entre registros. Archiva su volumen coherente antes de cualquier purga operativa de builds. Conserva recibos SQL y evidencia de entrega.

Para SQLite de métricas, usa la API de backup de SQLite y verifica integridad. Durante el backup coordinado del generador detén API y worker, espera su cierre y archiva el volumen completo con SQLite, fuentes y ZIP juntos. Archiva delivery-data con el worker de entrega detenido. Copia también el acta del dominio Vercel y sus revisiones. El siguiente ejemplo escribe un snapshot SQLite consistente en la carpeta temporal del contenedor y lo extrae hacia el directorio de respaldo privado.

```bash
d exec -T metrics python - backup /data/cms/events.sqlite "/tmp/events-$STAMP.sqlite" < infra/production/sqlite_ops.py
d cp "metrics:/tmp/events-$STAMP.sqlite" "$BACKUP/events.sqlite"
python infra/production/sqlite_ops.py check "$BACKUP/events.sqlite"
d exec -T metrics python - purge-metrics /data/cms/events.sqlite < infra/production/sqlite_ops.py
```

Consulta [Activación de métricas y retención](METRICAS.md) para programar la purga diaria de observaciones de más de 90 días y preparar el perímetro antes de exponer la ingesta.

Programa la purga de vistas mayores a 90 días, también cuando no hay tráfico. Recoge checksums de las copias, define vencimiento para respaldo y fichero temporal y activa métricas solo después de aprobar consentimiento. Para restaurar, detén los procesos afectados, monta una copia en un volumen nuevo, comprueba integridad y valida los checksums de ZIP, inventario y active.json contra PostgreSQL y el marcador servido. Arranca en modo aislado antes de reabrir el proxy. Conserva la copia anterior hasta verificar el resultado.

## Puntos de autorización

Aprueba en este orden la elegibilidad de los planes con $0 MXN, el ensayo Linux/Docker con la versión objetivo, la restauración y conciliación de históricos, los orígenes y las credenciales, la primera promoción, la política de métricas y la eventual retirada de GitHub Pages. El material De Local a Producción Real se usó para separar servidor ASGI, supervisor, CORS y observabilidad. El ensayo de una sola VM conserva un punto único de fallo.

## Código fuente de la versión operativa

Al habilitar acceso a los servicios, ofrece un enlace visible al código fuente correspondiente al commit que ejecuta esa versión. Conserva las referencias de ambos repositorios, las instrucciones de construcción y los parches locales aplicados al despliegue. Mantén fuera los datos privados y la configuración con credenciales. [AGPL-3.0](../../LICENSE)
