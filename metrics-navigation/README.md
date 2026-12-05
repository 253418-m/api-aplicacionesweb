# Métricas de navegación

El servicio registra observaciones públicas en SQLite. El Core consulta los agregados por HTTP y el dashboard usa la API autenticada del Core.

Inicia producción con su propia base analítica. El SQLite de la demostración contiene navegación sintética y queda fuera de esa migración. Las impresiones y la taxonomía de ciclo de vida siguen pendientes de acuerdo contractual. Cero indica cobertura sin visitas y un valor nulo indica falta de observaciones.

## Configuración

- Instala requirements.txt en un entorno virtual. En Metrics Navigation configura METRICS_DB_PATH en un volumen privado y persistente. METRICS_ALLOWED_ORIGINS contiene los orígenes públicos exactos separados por comas.
- Genera dos valores aleatorios independientes de al menos 32 bytes. Comparte METRICS_ROUTE_SECRET entre el colector, el registro de fuentes y el worker del generador. Comparte METRICS_QUERY_TOKEN entre el colector y el Core.
- Configura METRICS_SERVICE_ORIGIN en el Core y GENERATOR_METRICS_ORIGIN al registrar fuentes. Usa HTTPS fuera de loopback. Ejecuta desde metrics-navigation/ mediante python -m uvicorn metrics_navigation.main:create_app --factory --host 127.0.0.1 --port 8017 --no-access-log.
- Registra las fuentes y genera otro artefacto. El generador añade el contexto firmado a la salida validada de Quarto. El render directo de fuentes para GitHub Pages carece de ese contexto.
- Para medir clics de acceso, configura GENERATOR_PUBLIC_ADMIN_URL con la URL HTTPS de la consola antes de registrar las fuentes. Es el único objetivo instrumentado y mide la salida hacia la consola desde /cms/. La autenticación posterior queda fuera de la medición.

## Endpoints

- GET /health verifica la lectura de SQLite. GET /v1/beacon.js sirve el script público. POST /v1/collect acepta text/plain de hasta 2048 bytes con origen permitido y contexto firmado. El presupuesto global de ingesta es de 1200 mensajes por minuto.
- GET /v1/reports requiere Bearer técnico. Admite intervalos UTC [date_from, date_to) de 1 a 90 días y filtros de proyecto y documento. La consulta se acota a 200 000 observaciones. GET /api/v1/metrics exige sesión administrativa y expone resumen, tendencia y hasta diez rutas.
- GET /api/v1/documents/{document_id}/metrics exige sesión administrativa y devuelve 409 para BORRADOR y EN_REVISION. Publicados y archivados admiten consultas históricas. Sin instrumentación de anuncios ni taxonomía de ciclo de vida ratificada, devuelve 503 METRICS_INCOMPLETE con los valores observados y los campos ausentes. Devuelve 504 METRICS_TIMEOUT al agotar el presupuesto de 15 s y 502 ante respuesta incompatible o fallo de la credencial técnica. El Core carece de persistencia analítica.

## Fórmulas

| Indicador | Cálculo |
| --- | --- |
| Visitas | Recuento por identificador de vista. Se atribuye al día UTC de recepción y a la ruta firmada. |
| Visitantes | Cardinalidad de pseudónimos dentro de un proyecto. El agregado multiproyecto carece de una identidad de visitante compartida y devuelve el campo vacío. |
| Permanencia | Promedio del tiempo visible entre vistas con señal, redondeado a segundos. El acumulado máximo evita sumar reintentos. |
| Rebote | 10 000 × sesiones elegibles con una vista y menos de 10 s visibles ÷ sesiones elegibles cuya vista de entrada cae en el ámbito. El navegador rota la sesión tras 30 min sin navegar o 4 h de duración. Se exigen 30 min desde la última vista y margen alrededor del intervalo. Una sesión de vista única necesita una señal de permanencia. |
| Conversión | 10 000 × sesiones con clic ÷ sesiones con vistas que incluían el objetivo. Un objetivo habilitado sin clics da cero. |
| Referencia | Huella de la versión de consulta, ámbito, intervalo y observaciones devueltas. |

El informe devuelve visitas y permanencia por proyecto. La permanencia se calcula a partir de las observaciones individuales de cada alcance. El parámetro opcional `q` busca por ruta antes de aplicar el límite del ranking y conserva las demás series del informe.

Un día sin observaciones queda como dato ausente. Las rutas históricas se miden por proyecto sin asignarles un documento ficticio. El bloqueo de scripts, el almacenamiento restringido y la pérdida de red limitan la cobertura.

## Privacidad y operación

Las páginas instrumentadas solo cargan el beacon tras una aceptación explícita. El visitante puede cambiar su preferencia en «Privacidad de estadísticas» y la retirada corta el envío y borra los perfiles del origen, incluso entre pestañas. GPC, DNT y el almacenamiento inaccesible desactivan la medición. El beacon evita iframes y usa identificadores aleatorios por proyecto que rotan cada 30 días. El envío omite cookies, URL actual, parámetros, referrer y contenido editorial. El servicio carece de campos de IP y user agent. Limita consultas a 90 días y purga filas previas al recibir tráfico. La [purga programada](../infra/production/METRICAS.md) cubre periodos sin tráfico.

Antes de habilitarlo en producción, define el consentimiento según el destino, configura TLS, volumen persistente, purga periódica, retención de logs y límites en el proxy. La firma limita la atribución aceptada. El canal público de escritura sigue expuesto a tráfico fabricado ajeno a la navegación. El objetivo representa clics observados.
