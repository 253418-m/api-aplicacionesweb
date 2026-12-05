# Activación de métricas y retención

Mantén cerrada la ruta pública de ingesta hasta autorizar la activación. Ensaya el artefacto y el colector con un origen exacto de pruebas y SQLite desechable. En DevTools, comprueba la ausencia de solicitudes antes de aceptar, la ingesta tras aceptar, la retirada entre dos pestañas y la disponibilidad del control en móvil. Si el sitio aplica CSP, autoriza el script de consentimiento con el hash de su contenido exacto y autoriza el origen analítico en `script-src` y `connect-src`.

## Purga diaria con systemd

Coloca las dos unidades en `/etc/systemd/system/`. Sustituye `/srv/cms/api-aplicacionesweb` y la ruta de Docker por las del host. Usa el mismo directorio, archivo de entorno y nombre de proyecto de Compose que en el despliegue.

`cms-metrics-purge.service`

```ini
[Unit]
Description=Purga de observaciones CMS de más de 90 días
Requires=docker.service
After=docker.service

[Service]
Type=oneshot
WorkingDirectory=/srv/cms/api-aplicacionesweb
StandardInput=file:/srv/cms/api-aplicacionesweb/infra/production/sqlite_ops.py
ExecStart=/usr/bin/docker compose --env-file /etc/cms/production.env -f infra/production/compose.yaml exec -T metrics python - purge-metrics /data/cms/events.sqlite
TimeoutStartSec=2min
```

`cms-metrics-purge.timer`

```ini
[Unit]
Description=Purga diaria de observaciones del CMS

[Timer]
OnCalendar=*-*-* 03:30:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
```

```sh
sudo systemd-analyze verify /etc/systemd/system/cms-metrics-purge.service /etc/systemd/system/cms-metrics-purge.timer
sudo systemctl daemon-reload
sudo systemctl enable --now cms-metrics-purge.timer
systemctl list-timers cms-metrics-purge.timer
sudo journalctl -u cms-metrics-purge.service -n 20
```

La unidad usa el volumen del colector y registra el número de filas eliminadas. Si el contenedor está detenido, la ejecución falla y queda registrada. Para ejecutar la purga al recuperarlo, usa `sudo systemctl start cms-metrics-purge.service`. Aplica también el calendario de vencimiento de [respaldos](README.md#6-respaldos-periódicos-y-restauración).

## Perímetro

Caddy usa el [Caddyfile del repositorio](Caddyfile), con un máximo de 2048 bytes, un límite de 32 solicitudes de ingesta concurrentes y registro de acceso omitido en el host analítico. El colector aplica además su presupuesto global de 1200 eventos válidos por minuto. Conserva el límite perimetral por cliente del entorno. [Límites de Caddy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#passive-health-checks)

Para un entorno que ya usa Nginx, incorpora estas reglas en el host TLS analítico. Ajusta el upstream privado al namespace local. La zona global limita por nombre de servidor sin usar IP como clave. [Límites de Nginx](https://nginx.org/en/docs/http/ngx_http_limit_req_module.html)

```nginx
# En http {}
limit_req_zone $server_name zone=cms_ingest:1m rate=20r/s;

# En el server TLS dedicado
access_log off;
location = /v1/beacon.js {
    limit_except GET { deny all; }
    proxy_pass http://127.0.0.1:8017;
}
location = /v1/collect {
    limit_except POST OPTIONS { deny all; }
    client_max_body_size 2048;
    client_body_timeout 8s;
    proxy_connect_timeout 3s;
    proxy_read_timeout 8s;
    limit_req zone=cms_ingest burst=40 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8017;
}
location / { return 404; }
```

Mantén `/v1/reports` y `/health` en la red privada y conserva el token técnico de consulta. Mantén fuera de registros persistentes del perímetro la IP, el user agent y los cuerpos de analítica.

## Activación posterior autorizada

1. Usa la función `d` de [operación de producción](README.md). Ejecuta `d build generator-api metrics`. En el archivo de entorno gestionado, configura `GENERATOR_METRICS_ORIGIN` con el origen HTTPS analítico y confirma que `PUBLIC_HOST` corresponde al único origen público autorizado.
2. Ejecuta `d run --rm --no-deps source-register` conservando las exclusiones ya aprobadas y actualiza `DELIVERY_SOURCE_REVISION` con el digest resultante. En una ventana de mantenimiento, pausa el publicador y ejecuta `d up -d --force-recreate core review-agent review-worker generator-api generator-worker preview metrics delivery-worker`. El Core y el worker de entrega reciben el digest y los servicios que comparten el namespace de Core se recrean juntos. Sigue el flujo de [publicación automática](rehearsal/README.md) para reanudar el supervisor.
3. Activa y verifica el temporizador. Valida Caddy con `d run --rm --no-deps --entrypoint caddy proxy validate --config /etc/caddy/Caddyfile --adapter caddyfile` o Nginx con `sudo nginx -t`. Tras autorizar la apertura, aplica el proxy mediante `d up -d proxy` si es nuevo, `d exec -T proxy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile` si ya está activo, o `sudo systemctl reload nginx` para Nginx. Comprueba que el beacon responde y los reportes quedan fuera del perímetro.
4. Usa la siguiente entrega editorial autorizada para regenerar el artefacto público con el nuevo registro de fuentes. Sigue el flujo automático o los comandos de [staging, verificación y promoción](README.md#proyecto-público). La revisión 14 solo incorpora el consentimiento cuando se publica un artefacto nuevo. No envíes eventos de prueba a producción.
