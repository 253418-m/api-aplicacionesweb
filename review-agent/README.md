# Agente de revisión editorial

Servicio FastAPI independiente para analizar texto en español. Requiere Python 3.11 o posterior. El CMS Core despacha encargos y entrega el dictamen por HTTP mediante un proceso independiente.

## Ejecución local

Desde este directorio, en PowerShell:

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:REVIEW_AGENT_TOKEN = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m uvicorn review_agent.main:create_app --factory --host 127.0.0.1 --port 8010
~~~

Para ejecutar únicamente el servicio se puede instalar `requirements.txt`. El proceso exige `REVIEW_AGENT_TOKEN` con 32–256 caracteres del alfabeto base64url. El servicio trabaja en memoria y usa el token solo para autenticar solicitudes. Los errores de validación omiten el contenido de entrada.

## Operaciones y encargo

- `GET /health` devuelve `200 {"status":"ok"}` con el proceso configurado.
- `POST /v1/reviews` recibe JSON y Bearer. Devuelve `200` con la correlación y `report`. Credencial inválida o ausente `401`, cuerpo superior a 512 KiB `413`, otro tipo de medio `415`, encargo inválido `422`. La instantánea admite hasta 500 fragmentos y 120 000 caracteres sumando texto y alt. El dictamen conserva hasta los primeros 500 hallazgos en orden de análisis.

Ejemplo de solicitud sintética:

~~~json
{
  "review_request_id": "019ad9b2-a81d-724b-864e-d8cc18326c92",
  "document_id": "019ad9b2-a81e-786c-9b71-635cd844d4c8",
  "editorial_version": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "language": "es",
  "snapshot": {
    "title": "Edición",
    "slug": "edicion",
    "content_type": "POST",
    "site_key": "personal-blog",
    "template_id": "019ad9b2-a81f-7d20-b0f8-a70ca215fa4e",
    "metadata_values": {},
    "fragments": [
      {"block_id": null, "block_type": "MARKDOWN_LEGACY", "order_index": 1, "text": "La la edición es clara."}
    ]
  }
}
~~~

La respuesta repite los tres campos de correlación. El objeto `report` puede validarse con el esquema de dictamen del Core y tiene `report_id` UUIDv7, `audited_at` UTC y `findings`. Para el ejemplo, el hallazgo es `{"code":"repeated_word","severity":"error","message":"Palabra consecutiva repetida: «La».","line":1}`. Se usa `block_id` si viene del encargo y `line` solo en Markdown heredado, con numeración desde 1. En el callback futuro, `review_request_id` corresponde a `Review-Request-Id` y `editorial_version` a `Review-Version`.

## Reglas y alcance

El motor detecta repeticiones consecutivas, espaciado irregular, signos consecutivos de coma, punto y coma o dos puntos, encabezados vacíos y saltos entre niveles conocidos. Sugiere revisar títulos consecutivos iguales y tramos de más de 35 palabras en una línea sin pausa final. Evalúa coherencia del alt de imágenes estructuradas con marca decorativa explícita. Un alt vacío en Markdown genera una sugerencia porque una imagen podría ser decorativa.

El analizador usa heurísticas locales. Omite bloques `CODE`, código Markdown delimitado o indentado, front matter reconocido, citas, tablas delimitadas con barra inicial y fragmentos técnicos como URLs y código en línea. El análisis ocurre sobre texto sin renderizar, descargar recursos o ejecutar contenido. La cobertura de Markdown es parcial y la legibilidad es una señal editorial. La corrección ortográfica completa queda fuera del alcance.

Las solicitudes nuevas del Core incluyen encabezados y evidencia alternativa de imágenes con sus IDs de bloque. Las instantáneas anteriores se analizan con la información que ya contienen. El agente genera un dictamen nuevo por análisis, con hallazgos reproducibles. El worker guarda el dictamen aceptado antes de iniciar el callback y reutiliza su ID, timestamp, hallazgos y clave idempotente durante la entrega.

## Worker del CMS Core

El Core y el worker usan la misma base de datos, con la migración `0008_add_review_dispatch` aplicada. Configura estos valores en el entorno de sus respectivos procesos:

| Proceso | Variables |
| --- | --- |
| Review Agent | `REVIEW_AGENT_TOKEN` |
| CMS Core HTTP | `EDITORIAL_REVIEW_ENABLED=true` y `REVIEW_CALLBACK_TOKEN`, además de su configuración habitual |
| Worker, desde `cms-api/` | `REVIEW_WORKER_ENABLED=true`, `EDITORIAL_REVIEW_ENABLED=true`, `REVIEW_AGENT_URL`, `REVIEW_CALLBACK_URL`, `REVIEW_AGENT_TOKEN` y `REVIEW_CALLBACK_TOKEN`, además de la configuración de base del Core |

Usa dos tokens distintos de 32 a 256 caracteres base64url. Las URLs son orígenes, por ejemplo `http://127.0.0.1:8010` para el agente y `http://127.0.0.1:8000` para el Core. HTTP se admite en loopback y HTTPS es obligatorio para otros destinos. El agente solo necesita su propio token.

Desde `cms-api/`, con las dependencias del Core instaladas:

~~~powershell
python -m app.cli.review_worker
~~~

`--once` permite procesar hasta una etapa por ejecución. El worker reclama cada etapa en una transacción corta mediante un lease renovado al reclamar. Un proceso posterior recupera el encargo cuando vence su lease y el token anterior queda cercado. El análisis y el callback tienen presupuestos de intentos independientes. Valores por defecto:

| Variable | Valor |
| --- | ---: |
| `REVIEW_HTTP_TIMEOUT_SECONDS` | 10 |
| `REVIEW_LEASE_SECONDS` | 30 |
| `REVIEW_MAX_ATTEMPTS` | 5 por etapa |
| `REVIEW_RETRY_BASE_SECONDS` | 2 |
| `REVIEW_RETRY_CAP_SECONDS` | 120 |
| `REVIEW_POLL_SECONDS` | 1 |

Timeout, errores de transporte, HTTP 408/425/429 y respuestas 5xx consumen un intento y esperan con retraso exponencial acotado. Los demás errores HTTP o de contrato son permanentes. El diagnóstico durable está en `review_requests.dispatch_status`, `dispatch_error`, `analysis_attempts` y `delivery_attempts`. Los estados terminales distinguen entrega confirmada, fallo, cancelación por invalidación y un resultado obsoleto por otro dictamen aceptado. Tras perder una respuesta, el worker vuelve a enviar el mismo callback. El Core deduplica mediante su recibo y, al vencer este, por la identidad y la carga exacta del dictamen conservado. El fallo del worker conserva la decisión editorial en el Core.
