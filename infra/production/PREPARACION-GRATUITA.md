# Preparación gratuita del CMS

El presupuesto de alojamiento es **$0 MXN**. El alcance es académico y no comercial. Las cuotas se verificaron el 1 de diciembre de 2026. Antes de crear un recurso, verifica el plan, las cuotas y el precio mostrado. Detén el proceso si requiere un plan pago, un dominio nuevo de pago, un crédito temporal o un uso que no autorice la institución.

## 1. Verificar cuentas y elegir el destino

| Componente | Opción gratuita y límite |
| --- | --- |
| Sitio público y Admin | Dos proyectos Hobby en la cuenta institucional Vercel existente, con las URL vercel.app incluidas. Hobby exige uso personal no comercial. La cuenta, el espacio y la política institucional deben permitir este uso. La CLI admite hasta 100 MB de carga estática por despliegue Hobby. [Plan](https://vercel.com/docs/plans/hobby) · [Límites](https://vercel.com/docs/limits) |
| Servicios y PostgreSQL | Una VM Oracle Always Free VM.Standard.A1.Flex en la región de origen. La cuota vigente es 1 500 horas de OCPU y 9 000 GB-horas al mes, equivalentes a 2 OCPU y 12 GB continuos. Se comparten 200 GB de almacenamiento de bloques entre volúmenes de arranque y datos. La capacidad puede agotarse y OCI puede reclamar VMs inactivas. La base Oracle Autonomous que se ofrece en Free Tier pertenece a otro motor. Aquí se usa PostgreSQL autogestionado. [Recursos Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) |
| PostgreSQL administrado alternativo | Neon Free tiene 1 GB y 100 CU-horas mensuales por proyecto, con ventana de restauración instantánea de 6 h. A 0,25 CU alcanza unas 400 horas al mes. Pausa los workers entre demostraciones para permitir el escalado a cero y vigila el consumo. Neon aloja la base. Core, Quarto, generador, SQLite, workers y WebSocket siguen en una VM o equipo local. [Precio y cuotas](https://neon.com/pricing) · [Restauración y capacidad](https://neon.com/blog/neon-free-plan-1-gb-per-project) |
| Contingencia | Equipo existente con Cloudflare Quick Tunnel. La URL rota, el servicio depende del equipo encendido y tiene 200 solicitudes simultáneas y límite de protocolo para SSE. Úsalo solo con cuentas y datos sintéticos y desactívalo al terminar. [Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) · [WebSockets](https://developers.cloudflare.com/network/websockets/) |

En la cuenta institucional, abre el selector de espacio en Vercel y comprueba en Settings → Billing que el espacio que usarás es Hobby y permite este proyecto. Verifica la conexión GitHub de la cuenta en las opciones de autenticación. Confirma el propietario y la visibilidad del repositorio en GitHub. Los repositorios privados tienen restricciones de colaboración en Hobby. Mantén desactivado el vínculo Git automático del proyecto público, que recibe artefactos precompilados mediante CLI. Si la política del espacio prohíbe los proyectos o la publicación por CLI, pide autorización al administrador institucional. Conserva la visibilidad del repositorio. [GitHub en Vercel](https://vercel.com/docs/git/vercel-for-github) · [Restricciones de colaboración](https://vercel.com/docs/deployments/troubleshoot-project-collaboration)

Para Oracle, revisa primero si ya existe una cuenta autorizada. La alta puede requerir verificación por teléfono y tarjeta. Elige región de origen disponible y confirma que VM, disco, red e IPv4 seleccionados están cubiertos por Always Free y que el costo mostrado es cero. Si falta capacidad o la verificación no está permitida, usa un equipo existente. Mantén respaldos fuera de la VM en almacenamiento autorizado dentro de la cuota disponible o en el equipo del usuario. [Inscripción y alcance](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm)

## 2. Ensayar Linux y PostgreSQL 16

En Windows se comprobó que WSL carece de distribución y que la virtualización no está habilitada. Docker, Podman y PostgreSQL 16 no están disponibles. Usa un Linux de laboratorio ya equipado con Docker Engine y Compose 2.24.4 o posterior. Un runner estándar público existente y autorizado también puede ejecutar una prueba aislada ARM64. No se requiere publicar un repositorio privado para obtenerla. [Runners estándar](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) · [Merge y override de Compose](https://docs.docker.com/reference/compose-file/merge/)

El Dockerfile ya fija Quarto 1.10.18 para AMD64 y ARM64. La imagen oficial de PostgreSQL tiene variante ARM64. Comprueba en la VM la resolución ARM64 de las imágenes, las ruedas Python y el render real, además de CPU, RAM y espacio. [Quarto 1.10.18](https://github.com/quarto-dev/quarto-cli/releases/expanded_assets/v1.10.18) · [PostgreSQL ARM64](https://hub.docker.com/r/arm64v8/postgres/)

Desde un checkout limpio autorizado, define CMS_FIXTURE_ENV con la ruta de un archivo protegido con POSTGRES_DB=cms_core, POSTGRES_USER=fixture_admin, una contraseña aleatoria de ensayo y POSTGRES_PORT=55793 o un puerto loopback libre. En ese archivo configura exclusivamente datos de ensayo. Comprueba la identidad del contenedor y su puerto antes de establecer DATABASE_URL y TEST_DATABASE_URL hacia esa instancia.

```bash
uname -m
docker version
docker compose version
docker compose -p cms-pg16-rehearsal --env-file "$CMS_FIXTURE_ENV" -f cms-api/compose.yaml config --quiet
docker compose -p cms-pg16-rehearsal --env-file "$CMS_FIXTURE_ENV" -f cms-api/compose.yaml up -d postgres
docker compose -p cms-pg16-rehearsal --env-file "$CMS_FIXTURE_ENV" -f cms-api/compose.yaml \
  exec -T postgres psql -U fixture_admin -d cms_core -c \
  "SELECT current_setting('server_version_num'),current_setting('data_directory'),system_identifier FROM pg_control_system()"
```

En una copia temporal ejecuta alembic upgrade head y current en la base limpia. Crea otra base desechable para el upgrade con históricos sintéticos, y otra para pg_restore. Ejecuta las pruebas dirigidas de migración y entrega, comprueba plantillas y snapshots, y aplica la auditoría SQL de la [guía operativa](README.md). Ejecuta también docker compose config --quiet, build de los servicios, healthchecks, Quarto real y un ensayo de empaquetado y bloqueo de promoción con fixtures. Conserva los resultados; detén solo ese proyecto con docker compose -p cms-pg16-rehearsal y los mismos archivos seguido de stop. Si un origen real usa PostgreSQL 18, selecciona la misma versión mayor para la futura restauración o valida por separado el downgrade. El ensayo de 16 no autoriza restaurar datos de 18 sobre 16.

## 3. Secuencia futura de despliegue

1. **Preparar el checkout.** Aplica la selección de archivos de la sección 5. Comprueba Settings → Pages en GitHub antes de publicar cualquier cambio de workflow. Mantén Pages activo.
2. **Reservar los dos proyectos Hobby, tras autorización.** En el espacio comprobado, crea proyectos vacíos independientes para el sitio y la SPA. Anota sus URL incluidas para PUBLIC_HOST y ADMIN_HOST. Configura la entrega precompilada de la guía operativa con la sesión de CLI de la misma cuenta. Antes de cargar verifica plan, IDs, cuenta, tamaño de salida y que --skip-domain preserve el alias. Si se vincula Git al Admin, fija Root Directory en cms-admin, permite únicamente el origen API esperado y valida permisos. La vía precompilada prescinde de importar Git para los dos proyectos.
3. **Seleccionar VM y orígenes.** Solo con aprobación, en OCI elige Linux ARM64 en la región de origen, la forma A1, presupuesto de 2 OCPU/12 GB y disco dentro de cuota. Mantén red y firewall según la guía. Usa nombres DNS existentes que la institución autorice para API, preview y métricas. Las URL vercel.app son para los dos frontends. Si careces de nombres DNS o capacidad OCI, adopta la demo local de la sección 4 sin comprar un dominio. La opción de nombres reutilizados permite HTTPS persistente; la demo tiene URL efímera.
4. **Inicializar PostgreSQL y servicios.** Para PostgreSQL en OCI combina compose.yaml con compose.oci.yaml. Carga el archivo privado de production.env y, a continuación, el de free.env. Ejecuta d config --quiet y d up -d postgres. Crea el rol cms_app con contraseña independiente mediante psql local del contenedor, y concede conexión, USAGE del esquema y DML sobre tablas y secuencias, también como privilegios predeterminados del rol dueño. Configura CMS_DATABASE_URL con cms_app y host postgres en la red privada. Usa la conexión del dueño para Alembic en un proceso puntual. Si eliges Neon Free, crea únicamente un proyecto Free autorizado con la versión verificada, usa las conexiones directas con TLS y omite compose.oci.yaml. Migra y restaura solo tras la aprobación de la base destino. Registra fuentes, arranca Core y workers, y verifica seed y eligibilidad editorial según la [guía operativa](README.md).
5. **Verificar backend y Admin.** Confirma DNS/TLS o túnel, CORS exacto de la URL Admin, login y WebSocket. Configura el build Vite con VITE_API_BASE_URL igual al origen HTTPS del Core y sube solo el output compilado al proyecto Admin. Confirma rutas directas y login antes de promocionar su alias.
6. **Publicar artefacto público, tras autorización.** Conserva métricas deshabilitadas hasta aprobar consentimiento y origen. Empaqueta una revisión deseada verificada y comprueba que los archivos estáticos quedan por debajo de 100 MB. Usa stage, hold, verify y resume de la guía. Confirma el dominio estable, las rutas históricas y la revisión pública antes de registrar LIVE. Conserva GitHub Pages hasta la autorización específica de retirada. [CLI de despliegue](https://vercel.com/docs/cli/deploy)

Ejemplo del comando d en el perfil OCI. Define CMS_ENV y CMS_FREE_ENV como rutas privadas.

```bash
d() { docker compose --env-file "$CMS_ENV" --env-file "$CMS_FREE_ENV" \
  -f infra/production/compose.yaml -f infra/production/compose.oci.yaml "$@"; }
d config --quiet
d up -d postgres
d exec postgres psql -U cms_owner -d cms_core
```

Desde psql, crea el rol con LOGIN y usa el prompt oculto de contraseña. Aplica los permisos antes de abrir la API.

```sql
CREATE ROLE cms_app LOGIN;
\password cms_app
GRANT CONNECT ON DATABASE cms_core TO cms_app;
GRANT USAGE ON SCHEMA public TO cms_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO cms_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO cms_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cms_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO cms_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cms_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO cms_app;
```

Si la restauración autorizada elige PostgreSQL 18, prepara un volumen nuevo y revisa la ruta de datos del contenedor correspondiente. La imagen oficial 18 usa un layout distinto del volumen de 16. [Guía de la imagen oficial](https://hub.docker.com/_/postgres)

## 4. Demo local por HTTPS

Después de autorizar el ensayo, usa una base desechable independiente y credenciales sintéticas. Ejecuta los servicios solo en loopback siguiendo sus README. El Core escucha en 8000, preview en 8012 y el colector en 8017 si está configurado. El Caddyfile de demo enruta API, WSS y beacon por un único origen y excluye el callback del agente y la consulta privada de métricas. Inicia Caddy con caddy run --config infra/production/Caddyfile.tunnel --adapter caddyfile y, en otra terminal, ejecuta cloudflared tunnel --url http://127.0.0.1:8780. Para el equipo actual esto requiere disponer del binario cloudflared con autorización posterior. Quick Tunnel no requiere cuenta ni dominio Cloudflare. [Instrucciones oficiales](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)

Anota el host trycloudflare.com devuelto. Configura PREVIEW_WS_ORIGIN como wss://HOST y VITE_API_BASE_URL como https://HOST. Configura CORS_ALLOWED_ORIGINS en el Core y PREVIEW_ALLOWED_ORIGINS en preview con la URL exacta de la consola de demo. Reinicia únicamente los servicios sintéticos que carguen esas variables. Para practicar la entrega local nativa usa APP_ENV=development, una raíz de entrega desechable y omite DELIVERY_PUBLIC_ORIGIN.

Con Docker añade compose.tunnel.yaml después de compose.yaml, configura DEMO_TUNNEL_HOST y usa el proxy del contenedor. El único puerto publicado del proxy se limita a loopback. Para PostgreSQL local añade también compose.oci.yaml. El perfil Docker conserva la verificación de dominio del Bloque 6. Durante una demo sin Vercel usa PUBLIC_HOST=public.example.invalid y espera PENDING. Usa un dominio real del sitio solo tras aprobar su promoción. Mantén GENERATOR_METRICS_ORIGIN vacío si no hay un origen estable y autorizado. Al rotar el host se actualiza VITE_API_BASE_URL y se recompila Admin si estaba alojado. Termina el túnel y sus procesos de ensayo desde las terminales propias.

## 5. Selección para el futuro commit

- Incluye, por ruta explícita, fuentes y pruebas de cms-api, cms-admin, review-agent, live-preview, metrics-navigation y static-sites-generator, las migraciones incrementales ya existentes, los contratos locales, infra/, ejemplos de entorno vacíos, archivos de dependencias declarativas y las fuentes públicas Quarto aprobadas. Las dos PNG demo de images/cms/ provienen del Admin con datos sintéticos y alimentan la landing comercial.
- Mantén las especificaciones en design-spec/ en el repositorio si su propietario autoriza versionarlas. El generador y el paquete público las excluyen. Mantén fuera del commit referencias-material/, credenciales, entornos reales, dependencias instaladas, metadatos de Vercel, bases, respaldos, artefactos de ensayo y capturas privadas.
- Conserva el árbol docs/ histórico. Excluye de este commit de preparación sus cambios generados, incluida la eliminación local de la página PuraVida. No regeneres ni restaures docs/ como parte de la selección. Revisa editorialmente posts/cms-prueba-quarto/ y posts/cms-prueba-render/ antes de incorporarlos a un sitio público. Revisa el workflow de Pages antes de incorporarlo a main, donde un push puede activarlo.
- Comprueba la lista de archivos y el diff preparado, incluidos los cambios acumulados. Antes del futuro push aplica el escaneo de secretos autorizado por la institución. Un hallazgo confirmado exige retirar el secreto del candidato y rotarlo según el procedimiento de su propietario. Conserva solo huellas, rutas o reglas en informes de auditoría.
