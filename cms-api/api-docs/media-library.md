# Biblioteca multimedia

La biblioteca requiere el Bearer de un administrador activo. El proyecto es una etiqueta de filtro y carga. Un administrador puede reutilizar el recurso en otro proyecto. La portada es independiente del contrato de metadatos y está disponible únicamente en POST.

| Operación | Contrato |
| --- | --- |
| `POST /api/v1/media?site_key=…&name=…` | Cuerpo binario `application/octet-stream`. Devuelve 201 con UUID, ruta canónica, dimensiones, tamaño, nombre, proyecto y fecha. 413 supera 10 MiB, 415 pide el tipo de transporte correcto, 422 indica contenido inválido y 503 indica almacenamiento o decodificador ocupado. |
| `GET /api/v1/media` | Filtros opcionales `site_key`, `q`, `limit` hasta 100 y cursor `before` con el último UUID recibido. |
| `GET /api/v1/media/{media_id}` | Metadatos del recurso activo. |
| `GET /api/v1/media/{media_id}/file` | WebP privado con verificación de tamaño y SHA-256. |
| `DELETE /api/v1/media/{media_id}` | Retiro lógico 204 si nunca tuvo vínculos editoriales. 409 si está protegido. |

Se decodifican JPEG, PNG y WebP de un fotograma. Se limitan el área a 24 megapíxeles, el lado a 8192 píxeles y la proporción a 12:1 antes de cargar la imagen. Se aplica la orientación EXIF, se redimensiona hasta 1920 píxeles por lado manteniendo proporciones y se crea un WebP sin copiar los metadatos originales. Cada carga escribe su propio UUID. El almacenamiento temporal y el destino final deben admitir enlaces duros dentro del mismo volumen para publicar el archivo completo de forma exclusiva.

Un bloque IMAGE conserva su esquema y acepta `images/media/{uuid}.webp` como ruta administrada. Un POST admite `cover` con `media_id`, `alt` y `caption` opcional. En PUT, omitir `cover` conserva la portada y enviar `null` la retira. El historial de referencias se conserva incluso si se quita una imagen de un documento. El cambio de portada pasa por If-Match, revisión, la plantilla congelada y la cola de entrega según el estado editorial.

El generador copia solo las imágenes declaradas en cada documento publicado del manifiesto. Verifica UUID, tamaño y SHA-256, y comprueba de nuevo el inventario del resultado. Los trabajos y ZIP previos conservan sus propios datos. La vista previa usa marcas inertes de WebSocket. React obtiene las imágenes con autorización y entrega WebP como datos al iframe aislado, con un límite de 24 imágenes distintas y 24 MiB por vista. Las imágenes históricas siguen usando las rutas públicas existentes.
