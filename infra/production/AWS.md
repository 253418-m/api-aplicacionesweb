# Preparación para AWS

El despliegue previsto utiliza un host Linux EC2 con Docker Compose y el proxy Caddy del repositorio. Elige un destino PostgreSQL privado, sea RDS o una instancia administrada por el operador. Para la migración ensayada parte de PostgreSQL 18 y verifica compatibilidad con la versión elegida. Conserva en el host volúmenes persistentes para medios, generador, entregas y métricas.

- Publica solamente HTTPS mediante Caddy. Restringe SSH a operadores autorizados y PostgreSQL al grupo de seguridad del host de aplicación. Usa TLS verificado para PostgreSQL remoto.
- Monta `PUBLIC_SOURCES_DIR` desde un checkout frontend fijado y de solo lectura. Provisiona secretos fuera del checkout mediante el mecanismo ya autorizado por el operador.
- Valida primero el modelo y sus volúmenes con Compose en Linux. Después comprueba migraciones, permisos de escritura, CORS, WebSocket, respaldos y activación en un entorno de ensayo.
- Confirma elegibilidad, presupuesto y límites en la cuenta antes de aprovisionar. El flujo de preparación local no requiere una cuenta AWS ni crea infraestructura.

[Operación de producción](README.md) · [EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/concepts.html) · [RDS para PostgreSQL](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_PostgreSQL.html)
