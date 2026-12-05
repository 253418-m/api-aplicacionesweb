# Ensayo Linux y publicación automática del sitio

El workflow manual usa el runner público estándar `ubuntu-24.04` y permisos `contents: read`. Usa el SHA del despacho para API y exige que descienda del commit `589771f32c08fb625b956498b80e1f3907602656`. Fija el frontend en `4070379cb39a23c0a67ed2b7b67e0e5ef758fbe3` y el registro Docker exige su manifiesto SHA-256. Las imágenes, PostgreSQL 16, el generador y Caddy proceden de los Compose de producción y PostgreSQL privado. Una sobrecapa mantiene el tráfico local mediante TLS con una CA del ensayo. [Runners estándar](https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job)

Después de autorizar los cambios y publicar el workflow en la rama por defecto, ejecútalo desde Actions o con la CLI. Esta fase registra un resumen de la ejecución en GitHub. Usa solo el contenido estático público fijado, registros y portadas generados durante el ensayo, claves efímeras y un destino Vercel simulado. No carga artefactos, respaldos ni contenido de la demo.

```bash
gh workflow run linux-rehearsal.yml --repo 253418-m/api-aplicacionesweb --ref main
gh run list --repo 253418-m/api-aplicacionesweb --workflow linux-rehearsal.yml --limit 5
gh run watch ID --repo 253418-m/api-aplicacionesweb --exit-status
```

En otra VM Linux desechable con Docker Engine, Compose 2.24.4 o posterior, Python con venv, OpenSSL, curl y sudo, usa `bash infra/production/rehearsal/run.sh /ruta/al/frontend-fijado`. El script reserva el 443 de loopback, agrega dominios `.test` a /etc/hosts de esa VM y destruye los volúmenes del proyecto de ensayo al terminar. Mide el tiempo de construcción de imágenes, el tiempo observado hasta compilar y activar cada revisión, los máximos muestreados de CPU y RAM por contenedor, la E/S, el tamaño de imágenes y el disco libre. El ensayo prueba revisión, preview WebSocket, idempotencia editorial, sustitución de portada, retiro, persistencia tras reinicio y conciliación tras perder la respuesta de una promoción aplicada.

## Publicador de Vercel

Core ya registra los cambios y verifica el dominio estable. El publicador local `publish_vercel.py` completa la etapa que faltaba. Prepara el paquete Build Output API, verifica el candidato, toma el bloqueo editorial y promueve. El worker comprueba marcador, hashes y rutas del dominio estable antes de avanzar el cursor. El publicador libera el bloqueo después de comprobar que el cursor y el puntero local coinciden. Durante una promoción incierta conserva el candidato, la revisión previa y el bloqueo. Al reiniciar verifica el dominio estable y concilia si la promoción ya ocurrió o reintenta el mismo candidato verificado si el dominio sigue en la revisión previa. Un marcador inesperado detiene la promoción para conciliación. El proceso usa un lock de archivo para excluir otro publicador en el mismo destino. [CLI de Vercel](https://vercel.com/docs/cli/deploying-from-cli)

Cuando se autorice producción, provisiona en el host una CLI de Vercel fijada y autenticada como operador con permiso para crear y promover entregas únicamente del proyecto público. Prepara el `.vercel/project.json` del proyecto autorizado y configura las credenciales de la CLI en el entorno privado del servicio. Usa un usuario que pueda leer los paquetes, insertar el enlace del proyecto y ejecutar Compose. Comparte la carpeta de exportación con el worker UID 10001 y configura sus permisos para ambos operadores. El directorio contiene estado del publicador y paquetes de entrega. Respalda el estado y aplica una retención a los paquetes ya conciliados. Un staging interrumpido antes de guardar su URL puede dejar un candidato sin promover.

```bash
python3 infra/production/publish_vercel.py --watch \
  --exports /srv/cms/release-export --origin https://www.example.invalid \
  --project-link /etc/cms/vercel-public-project.json -- \
  docker compose --env-file /etc/cms/production.env -f infra/production/compose.yaml
```

Ejecuta este comando como un servicio supervisado con reinicio tras fallos y espera entre reintentos. Coordina promociones y cambios de DNS con ese único servicio. Para intervención, detén el supervisor y sigue el procedimiento manual de conciliación. El candidato debe ser accesible por HTTPS para que el verificador lea sus rutas. Si aplica protección de despliegues, añade un mecanismo aprobado de acceso al verificador antes de habilitar el publicador. El ensayo usa el protocolo real de Core y un adaptador simulado. La CLI, sus permisos y los dominios de Vercel requieren un ensayo autorizado posterior.

## Dimensionamiento y requisitos

- **EC2.** Linux x86-64 con Docker y Compose. Punto de partida para cotizar, sujeto a las mediciones: 2 vCPU, 8 GiB y 30 GiB de gp3 con PostgreSQL externo. Mantén una sola compilación a la vez. La suma de límites de los servicios de aplicación en Compose es 3.84 GiB y el PostgreSQL local añade hasta 2 GiB, antes de Caddy, Docker y el sistema. Cotiza 730 horas mensuales, gp3 provisionado, IPv4 pública, tráfico, instantáneas y PostgreSQL separado. Revisa elegibilidad y créditos de la cuenta antes de asumir coste cero. [EC2 T3](https://aws.amazon.com/ec2/instance-types/t3/) · [Uso gratuito de EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html)
- **Red y datos.** Asigna DNS a API, Preview y Métricas en EC2 con HTTPS y WSS mediante Caddy. Abre 80/443 y restringe la administración. PostgreSQL privado por 5432 con reglas de red y TLS verificado. Separa el rol de migración del rol de aplicación. Persiste volúmenes de entrega, generador, métricas SQLite, multimedia WebP y Caddy. Verifica backups y restauración. Completa `production.env.example` en un archivo privado y fija la revisión de fuentes y los orígenes exactos.
- **Vercel.** Dos proyectos. Admin construye Vite desde `cms-admin/` con `VITE_API_BASE_URL` y `VITE_PUBLIC_SITE_BASE_URL`. El sitio público recibe solo paquetes precompilados y omite builds automáticos de Git. Configura los dominios Admin/público y comprueba CORS, WSS, protección de candidatos y caché. Consumo inicial: un despliegue estático por revisión publicada o retirada y uno de Admin por versión. Estima transferencia como bytes del paquete por entrega más bytes servidos por visitas. Vercel Hobby está sujeto a que el uso sea personal y no comercial. Si el destino o su uso requiere un plan de pago, detén la preparación de alta. [Límites de Vercel](https://vercel.com/docs/limits) · [Plan Hobby](https://vercel.com/docs/plans/hobby)
